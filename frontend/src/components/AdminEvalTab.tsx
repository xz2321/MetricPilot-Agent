import { useEffect, useMemo, useRef, useState } from "react";
import {
  CheckCircle2,
  FlaskConical,
  Loader2,
  Play,
  RefreshCw,
  Trash2,
  Upload,
  XCircle,
} from "lucide-react";
import {
  deleteEvalRun,
  fetchEvalDatasets,
  fetchEvalRunDetail,
  fetchEvalRuns,
  startEvalRun,
  uploadEvalDataset,
} from "../lib/api";
import type { EvalDatasetSummary, EvalRunSummary, KnowledgeBaseSummary } from "../types/api";
import { EChartsCanvas } from "./EChartsCanvas";

interface AdminEvalTabProps {
  knowledgeBases: KnowledgeBaseSummary[];
}

export function AdminEvalTab({ knowledgeBases }: AdminEvalTabProps) {
  const [datasets, setDatasets] = useState<EvalDatasetSummary[]>([]);
  const [runs, setRuns] = useState<EvalRunSummary[]>([]);
  const [datasetName, setDatasetName] = useState("");
  const [kbId, setKbId] = useState(knowledgeBases[0]?.id || "retail_demo");
  const [mode, setMode] = useState<"sql_ground_truth" | "live_agent">("sql_ground_truth");
  const [limit, setLimit] = useState(15);
  const [starting, setStarting] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadNotice, setUploadNotice] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expandedRun, setExpandedRun] = useState<EvalRunSummary | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const trendOption = useMemo(() => {
    const completed = [...runs]
      .filter((r) => r.status === "completed")
      .slice(0, 12)
      .reverse();
    if (completed.length === 0) return null;
    const labels = completed.map((r, i) => `#${i + 1} ${r.model_label.slice(0, 12)}`);
    return {
      tooltip: { trigger: "axis" },
      legend: { data: ["通过率(%)", "数字忠实度(%)", "均耗时(s)"], bottom: 0 },
      grid: { left: 48, right: 48, top: 24, bottom: 52 },
      xAxis: { type: "category", data: labels },
      yAxis: [
        { type: "value", name: "比率(%)", min: 0, max: 100 },
        { type: "value", name: "耗时(s)", min: 0 },
      ],
      series: [
        {
          name: "通过率(%)",
          type: "bar",
          barMaxWidth: 26,
          data: completed.map((r) => Number((r.pass_rate * 100).toFixed(1))),
        },
        {
          name: "数字忠实度(%)",
          type: "bar",
          barMaxWidth: 26,
          data: completed.map((r) => Number((r.avg_faithfulness * 100).toFixed(1))),
        },
        {
          name: "均耗时(s)",
          type: "line",
          yAxisIndex: 1,
          smooth: true,
          data: completed.map((r) => Number((r.avg_latency_ms / 1000).toFixed(2))),
        },
      ],
    };
  }, [runs]);

  const handleUploadDataset = async (file: File) => {
    setUploading(true);
    setError(null);
    setUploadNotice("");
    try {
      const ds = await uploadEvalDataset(file);
      await loadAll();
      setDatasetName(ds.name);
      setKbId(ds.knowledge_base_id || kbId);
      setUploadNotice(`已导入评测集「${ds.label}」（${ds.total_cases} 题）`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "上传评测集失败");
    } finally {
      setUploading(false);
    }
  };

  const loadAll = async () => {
    setLoading(true);
    setError(null);
    try {
      const [ds, rs] = await Promise.all([fetchEvalDatasets(), fetchEvalRuns()]);
      setDatasets(ds);
      setRuns(rs);
      if (ds.length > 0 && !datasetName) {
        const preferred = ds.find((d) => d.gold_sql_cases > 0) || ds[0];
        setDatasetName(preferred.name);
        setKbId(preferred.knowledge_base_id || knowledgeBases[0]?.id || "retail_demo");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载评测数据失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadAll();
  }, []);

  useEffect(() => {
    if (!runs.some((r) => r.status === "running")) return;
    const timer = window.setInterval(() => {
      void fetchEvalRuns().then(setRuns).catch(() => undefined);
    }, 3500);
    return () => window.clearInterval(timer);
  }, [runs]);

  const handleRun = async () => {
    if (!datasetName) return;
    setStarting(true);
    setError(null);
    try {
      const created = await startEvalRun({
        dataset_name: datasetName,
        knowledge_base_id: kbId,
        mode,
        limit,
      });
      setRuns((prev) => [created, ...prev]);
      if (created.details) {
        setExpandedRun(created);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "启动评测失败");
    } finally {
      setStarting(false);
    }
  };

  const handleInspect = async (runId: string) => {
    if (expandedRun?.id === runId) {
      setExpandedRun(null);
      return;
    }
    try {
      const detail = await fetchEvalRunDetail(runId);
      setExpandedRun(detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载详情失败");
    }
  };

  const handleDelete = async (runId: string) => {
    try {
      await deleteEvalRun(runId);
      setRuns((prev) => prev.filter((r) => r.id !== runId));
      if (expandedRun?.id === runId) setExpandedRun(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    }
  };

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs font-semibold text-slate-800">
            <FlaskConical className="h-4 w-4 text-indigo-600" />
            在线评测中心（Eval Workbench）
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <input
              ref={fileInputRef}
              type="file"
              accept=".json"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = "";
                if (file) void handleUploadDataset(file);
              }}
            />
            <button
              type="button"
              disabled={uploading}
              onClick={() => fileInputRef.current?.click()}
              className="inline-flex items-center gap-1 rounded-md border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-[11px] font-medium text-indigo-700 hover:bg-indigo-100 disabled:opacity-50"
            >
              {uploading ? (
                <Loader2 className="h-3 w-3 animate-spin" />
              ) : (
                <Upload className="h-3 w-3" />
              )}
              上传评测集 (.json)
            </button>
            <button
              type="button"
              onClick={() => void loadAll()}
              className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-[11px] text-slate-600 hover:bg-slate-50"
            >
              <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} />
              刷新
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-2.5 text-xs sm:grid-cols-5">
          <select
            value={datasetName}
            onChange={(e) => {
              const name = e.target.value;
              setDatasetName(name);
              const found = datasets.find((d) => d.name === name);
              if (found?.knowledge_base_id) setKbId(found.knowledge_base_id);
            }}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 sm:col-span-2"
          >
            {datasets.map((d) => (
              <option key={d.name} value={d.name}>
                {d.label} ({d.name} · {d.total_cases} 题)
              </option>
            ))}
          </select>
          <select
            value={mode}
            onChange={(e) => setMode(e.target.value as "sql_ground_truth" | "live_agent")}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5"
          >
            <option value="sql_ground_truth">SQL 基准健康校验 (0 Token)</option>
            <option value="live_agent">实时 Agent 评测 (消耗 Token)</option>
          </select>
          <input
            type="number"
            min={1}
            max={100}
            value={limit}
            onChange={(e) => setLimit(Number(e.target.value) || 10)}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5"
            title="抽样题目上限"
          />
          <button
            type="button"
            disabled={starting || !datasetName}
            onClick={() => void handleRun()}
            className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            {starting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5 fill-current" />}
            启动评测
          </button>
        </div>
      </div>

      {uploadNotice && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-700">
          {uploadNotice}
        </div>
      )}

      {error && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
          {error}
        </div>
      )}

      {trendOption && (
        <EChartsCanvas
          option={trendOption}
          title="模型与版本评测对比（通过率 / 忠实度 / 平均耗时）"
        />
      )}

      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
        <table className="min-w-full divide-y divide-slate-200 text-xs">
          <thead className="bg-slate-50">
            <tr>
              <th className="px-3 py-2 text-left font-semibold text-slate-600">时间</th>
              <th className="px-3 py-2 text-left font-semibold text-slate-600">评测集</th>
              <th className="px-3 py-2 text-left font-semibold text-slate-600">模型 / 模式</th>
              <th className="px-3 py-2 text-right font-semibold text-slate-600">通过率</th>
              <th className="px-3 py-2 text-right font-semibold text-slate-600">数字忠实度</th>
              <th className="px-3 py-2 text-right font-semibold text-slate-600">均耗时</th>
              <th className="px-3 py-2 text-right font-semibold text-slate-600">Token / 成本</th>
              <th className="px-3 py-2 text-center font-semibold text-slate-600">状态</th>
              <th className="px-3 py-2 text-right font-semibold text-slate-600">操作</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {runs.length === 0 ? (
              <tr>
                <td colSpan={9} className="py-8 text-center text-slate-400">
                  暂无评测记录，点击上方「启动评测」运行基准回归
                </td>
              </tr>
            ) : (
              runs.map((r) => (
                <tr key={r.id} className="hover:bg-slate-50/70">
                  <td className="whitespace-nowrap px-3 py-2 text-slate-500">
                    {r.created_at ? new Date(r.created_at).toLocaleString() : "-"}
                  </td>
                  <td className="px-3 py-2 font-mono text-[11px] text-slate-800">
                    {r.dataset_name}
                  </td>
                  <td className="px-3 py-2 text-slate-700">
                    <div className="font-medium">{r.model_label}</div>
                    <div className="text-[10px] text-slate-400">
                      {r.mode === "sql_ground_truth" ? "基准 SQL" : "Agent 实测"} · {r.knowledge_base_id}
                    </div>
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 text-right font-mono font-semibold text-indigo-700">
                    {r.status === "running"
                      ? "-"
                      : `${(r.pass_rate * 100).toFixed(1)}% (${r.passed_cases}/${r.total_cases})`}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 text-right font-mono text-emerald-700">
                    {r.status === "running" ? "-" : `${(r.avg_faithfulness * 100).toFixed(1)}%`}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 text-right font-mono text-slate-600">
                    {r.status === "running" ? "-" : `${(r.avg_latency_ms / 1000).toFixed(2)}s`}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 text-right font-mono text-[11px] text-slate-500">
                    {r.total_tokens.toLocaleString()} / ¥{r.estimated_cost_cny.toFixed(4)}
                  </td>
                  <td className="px-3 py-2 text-center">
                    <span
                      className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                        r.status === "completed"
                          ? "bg-emerald-50 text-emerald-700"
                          : r.status === "running"
                            ? "bg-indigo-50 text-indigo-700"
                            : "bg-rose-50 text-rose-700"
                      }`}
                    >
                      {r.status === "completed"
                        ? "完成"
                        : r.status === "running"
                          ? "运行中..."
                          : "失败"}
                    </span>
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 text-right">
                    <button
                      type="button"
                      onClick={() => void handleInspect(r.id)}
                      className="mr-1.5 rounded border border-slate-200 px-2 py-0.5 text-[10px] text-slate-700 hover:bg-slate-50"
                    >
                      {expandedRun?.id === r.id ? "收起" : "详情"}
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleDelete(r.id)}
                      className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                      title="删除记录"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {expandedRun && expandedRun.details && (
        <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2">
          <div className="flex items-center justify-between text-xs">
            <span className="font-semibold text-slate-900">
              逐题诊断明细：{expandedRun.dataset_name} ({expandedRun.passed_cases}/{expandedRun.total_cases})
            </span>
            <button
              type="button"
              onClick={() => setExpandedRun(null)}
              className="text-slate-400 hover:text-slate-700"
            >
              收起
            </button>
          </div>
          <div className="max-h-72 space-y-1.5 overflow-y-auto text-xs">
            {expandedRun.details.map((d) => (
              <div
                key={d.id}
                className={`rounded-lg border px-3 py-2 ${
                  d.passed
                    ? "border-emerald-200 bg-emerald-50/40"
                    : "border-rose-200 bg-rose-50/40"
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-start gap-1.5 min-w-0">
                    {d.passed ? (
                      <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600" />
                    ) : (
                      <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-600" />
                    )}
                    <div className="min-w-0">
                      <div className="font-medium text-slate-800">{d.query}</div>
                      <div className="text-[10px] text-slate-500">
                        {d.id} · 忠实度 {(d.faithfulness * 100).toFixed(0)}% · {d.latency_ms}ms · {d.row_count} 行
                      </div>
                      {d.error && (
                        <div className="mt-1 text-[10px] text-rose-700">{d.error}</div>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
