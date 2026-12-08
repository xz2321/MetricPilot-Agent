import { useEffect, useState } from "react";
import { FileSpreadsheet, Loader2, RefreshCw, Upload } from "lucide-react";
import { fetchJobs, retryJob, uploadDataFile } from "../../lib/api";
import type { IngestionJob, KnowledgeBaseSummary } from "../../types/api";

interface FileUploadTabProps {
  knowledgeBases: KnowledgeBaseSummary[];
  onOpenDraft: (draftId: string) => void;
}

export function FileUploadTab({ knowledgeBases, onOpenDraft }: FileUploadTabProps) {
  const [targetKbId, setTargetKbId] = useState("");
  const [kbName, setKbName] = useState("");
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [jobs, setJobs] = useState<IngestionJob[]>([]);

  const localKbs = knowledgeBases.filter(
    (kb) => !kb.datasource_kind || kb.datasource_kind === "local_dw"
  );

  const loadJobs = async () => {
    try {
      const list = await fetchJobs();
      setJobs(list);
    } catch {
      // ignore background poll errors
    }
  };

  useEffect(() => {
    void loadJobs();
  }, []);

  useEffect(() => {
    const hasActive = jobs.some(
      (j) => j.status === "queued" || j.status === "running"
    );
    if (!hasActive) return;
    const timer = setInterval(() => {
      void loadJobs();
    }, 1500);
    return () => clearInterval(timer);
  }, [jobs]);

  const handleFile = async (file: File | undefined) => {
    if (!file) return;
    setUploading(true);
    setError(null);
    try {
      await uploadDataFile(
        file,
        targetKbId ? undefined : kbName,
        targetKbId || undefined
      );
      setKbName("");
      await loadJobs();
    } catch (err) {
      setError(err instanceof Error ? err.message : "上传失败");
    } finally {
      setUploading(false);
    }
  };

  const handleRetry = async (jobId: string) => {
    setError(null);
    try {
      await retryJob(jobId);
      await loadJobs();
    } catch (err) {
      setError(err instanceof Error ? err.message : "重试失败");
    }
  };

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-dashed border-slate-300 bg-slate-50/70 p-5">
        <div className="grid gap-3 sm:grid-cols-3">
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">
              导入目标知识库
            </label>
            <select
              value={targetKbId}
              onChange={(e) => setTargetKbId(e.target.value)}
              className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-800 outline-none focus:border-indigo-500"
            >
              <option value="">新建知识库</option>
              {localKbs.map((kb) => (
                <option key={kb.id} value={kb.id}>
                  追加到：{kb.name} ({kb.table_count}表)
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">
              {targetKbId ? "目标知识库" : "新知识库名称（可选）"}
            </label>
            <input
              type="text"
              disabled={Boolean(targetKbId)}
              value={
                targetKbId
                  ? localKbs.find((k) => k.id === targetKbId)?.name || targetKbId
                  : kbName
              }
              onChange={(e) => setKbName(e.target.value)}
              placeholder="留空将由模型根据表内容自动命名"
              className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500 disabled:bg-slate-100 disabled:text-slate-500"
            />
          </div>
          <div className="flex items-end">
            <label className="flex w-full cursor-pointer items-center justify-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white transition hover:bg-indigo-500">
              {uploading ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Upload className="h-4 w-4" />
              )}
              <span>{uploading ? "上传中..." : "选择 .xlsx 或 .csv 文件导入"}</span>
              <input
                type="file"
                accept=".xlsx,.csv"
                disabled={uploading}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  void handleFile(f);
                  e.target.value = "";
                }}
                className="hidden"
              />
            </label>
          </div>
        </div>
        <p className="mt-2.5 text-[11px] text-slate-500">
          支持多 Sheet 工作簿及 UTF-8 / GBK 编码 CSV（最大 50 MB）。系统会自动做字段画像、外键推荐和指标口径推断，审核确认后写入知识库。
        </p>
      </div>

      {error && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
          {error}
        </div>
      )}

      <div className="space-y-2">
        <div className="flex items-center justify-between text-xs font-medium text-slate-600">
          <span>近期导入任务</span>
          <button
            type="button"
            onClick={() => void loadJobs()}
            className="inline-flex items-center gap-1 text-[11px] text-slate-500 hover:text-slate-800"
          >
            <RefreshCw className="h-3 w-3" />
            刷新
          </button>
        </div>

        {jobs.length === 0 ? (
          <div className="rounded-xl border border-slate-200 p-6 text-center text-xs text-slate-400">
            暂无文件导入记录
          </div>
        ) : (
          <div className="space-y-2">
            {jobs.map((job) => (
              <div
                key={job.id}
                className="rounded-xl border border-slate-200 bg-white p-3.5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <FileSpreadsheet className="h-4 w-4 text-indigo-600" />
                    <span className="text-xs font-semibold text-slate-900">
                      {job.filename}
                    </span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                        job.status === "succeeded"
                          ? "bg-emerald-50 text-emerald-700"
                          : job.status === "failed"
                            ? "bg-rose-50 text-rose-700"
                            : "bg-indigo-50 text-indigo-700"
                      }`}
                    >
                      {job.stage}
                    </span>
                  </div>

                  <div className="flex items-center gap-2">
                    {job.status === "failed" && (
                      <button
                        type="button"
                        onClick={() => void handleRetry(job.id)}
                        className="rounded-lg border border-amber-300 bg-amber-50 px-2.5 py-1 text-[11px] font-medium text-amber-800 hover:bg-amber-100"
                      >
                        重试导入
                      </button>
                    )}
                    {job.status === "succeeded" && job.draft_id && (
                      <button
                        type="button"
                        onClick={() => onOpenDraft(job.draft_id!)}
                        className="rounded-lg bg-slate-900 px-3 py-1 text-[11px] font-medium text-white hover:bg-slate-800"
                      >
                        审核并发布
                      </button>
                    )}
                  </div>
                </div>

                <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                  <div
                    className={`h-full transition-all ${
                      job.status === "failed"
                        ? "bg-rose-500"
                        : job.status === "succeeded"
                          ? "bg-emerald-500"
                          : "bg-indigo-600"
                    }`}
                    style={{ width: `${job.progress}%` }}
                  />
                </div>
                {job.error_message && (
                  <div className="mt-1.5 text-[11px] text-rose-600">
                    {job.error_message}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
