import { useEffect, useRef, useState } from "react";
import { FileSpreadsheet, Loader2, RefreshCw, Trash2, Upload } from "lucide-react";
import { clearJobs, deleteJob, fetchJobs, retryJob, uploadDataFile } from "../../lib/api";
import type { IngestionJob, KnowledgeBaseSummary } from "../../types/api";

interface FileUploadTabProps {
  knowledgeBases: KnowledgeBaseSummary[];
  onOpenDraft: (draftId: string) => void;
  onJobsChanged?: () => void;
}

export function FileUploadTab({
  knowledgeBases,
  onOpenDraft,
  onJobsChanged,
}: FileUploadTabProps) {
  const [targetKbId, setTargetKbId] = useState("");
  const [kbName, setKbName] = useState("");
  const [uploading, setUploading] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [jobs, setJobs] = useState<IngestionJob[]>([]);
  const [selectedJobIds, setSelectedJobIds] = useState<string[]>([]);
  const prevDraftIdsRef = useRef<string>("");

  const localKbs = knowledgeBases.filter(
    (kb) => !kb.datasource_kind || kb.datasource_kind === "local_dw"
  );

  const loadJobs = async (forceNotify = false) => {
    try {
      const list = await fetchJobs();
      setJobs(list);
      const validIds = new Set(
        list
          .filter((j) => j.status !== "queued" && j.status !== "running")
          .map((j) => j.id)
      );
      setSelectedJobIds((prev) => prev.filter((id) => validIds.has(id)));
      const nextKey = list
        .filter((j) => j.status === "succeeded" && j.draft_id)
        .map((j) => j.draft_id as string)
        .sort()
        .join(",");
      if (forceNotify || nextKey !== prevDraftIdsRef.current) {
        prevDraftIdsRef.current = nextKey;
        onJobsChanged?.();
      }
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

  const handleDelete = async (job: IngestionJob) => {
    if (!window.confirm(`确认删除导入记录「${job.filename}」？若关联未发布草稿也会一并清理。`)) {
      return;
    }
    setError(null);
    try {
      await deleteJob(job.id);
      await loadJobs();
      onJobsChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    }
  };

  const deletableJobs = jobs.filter(
    (j) => j.status !== "queued" && j.status !== "running"
  );
  const deletableCount = deletableJobs.length;
  const allJobsSelected =
    deletableCount > 0 && selectedJobIds.length === deletableCount;
  const someJobsSelected = selectedJobIds.length > 0 && !allJobsSelected;

  const toggleJobSelect = (jobId: string) => {
    setSelectedJobIds((prev) =>
      prev.includes(jobId) ? prev.filter((id) => id !== jobId) : [...prev, jobId]
    );
  };

  const handleToggleAllJobs = () => {
    if (allJobsSelected) {
      setSelectedJobIds([]);
    } else {
      setSelectedJobIds(deletableJobs.map((j) => j.id));
    }
  };

  const handleDeleteSelected = async () => {
    if (selectedJobIds.length === 0) return;
    if (
      !window.confirm(
        `确认删除选中的 ${selectedJobIds.length} 条导入记录？未发布草稿与暂存表将同步清理。`
      )
    ) {
      return;
    }
    setClearing(true);
    setError(null);
    try {
      await Promise.all(selectedJobIds.map((id) => deleteJob(id)));
      setSelectedJobIds([]);
      await loadJobs(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "批量删除失败");
    } finally {
      setClearing(false);
    }
  };

  const handleClearAll = async () => {
    if (deletableCount === 0) return;
    if (
      !window.confirm(
        `确认一键清空 ${deletableCount} 条导入记录？未发布草稿与暂存表将同步清理。`
      )
    ) {
      return;
    }
    setClearing(true);
    setError(null);
    try {
      await clearJobs();
      await loadJobs();
      onJobsChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "一键清空失败");
    } finally {
      setClearing(false);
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
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-medium text-slate-600">
          <div className="flex items-center gap-2.5">
            {deletableCount > 0 && (
              <label className="inline-flex cursor-pointer items-center gap-1.5 font-normal text-slate-600">
                <input
                  type="checkbox"
                  checked={allJobsSelected}
                  ref={(el) => {
                    if (el) el.indeterminate = someJobsSelected;
                  }}
                  onChange={handleToggleAllJobs}
                  className="cursor-pointer"
                />
                <span>全选</span>
              </label>
            )}
            <span>近期导入任务</span>
          </div>
          <div className="flex items-center gap-2">
            {selectedJobIds.length > 0 && (
              <button
                type="button"
                disabled={clearing}
                onClick={() => void handleDeleteSelected()}
                className="inline-flex items-center gap-1 rounded-md bg-rose-600 px-2.5 py-1 text-[11px] font-medium text-white transition hover:bg-rose-500 disabled:opacity-50"
              >
                {clearing ? (
                  <Loader2 className="h-3 w-3 animate-spin" />
                ) : (
                  <Trash2 className="h-3 w-3" />
                )}
                删除所选 ({selectedJobIds.length})
              </button>
            )}
            {deletableCount > 0 && (
              <button
                type="button"
                disabled={clearing}
                onClick={() => void handleClearAll()}
                className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-medium text-rose-600 transition hover:bg-rose-50 disabled:opacity-50"
              >
                {clearing ? (
                  <Loader2 className="h-3 w-3 animate-spin" />
                ) : (
                  <Trash2 className="h-3 w-3" />
                )}
                一键清空 ({deletableCount})
              </button>
            )}
            <button
              type="button"
              onClick={() => void loadJobs(true)}
              className="inline-flex items-center gap-1 text-[11px] text-slate-500 hover:text-slate-800"
            >
              <RefreshCw className="h-3 w-3" />
              刷新
            </button>
          </div>
        </div>

        {jobs.length === 0 ? (
          <div className="rounded-xl border border-slate-200 p-6 text-center text-xs text-slate-400">
            暂无文件导入记录
          </div>
        ) : (
          <div className="space-y-2">
            {jobs.map((job) => {
              const canDelete = job.status !== "queued" && job.status !== "running";
              const isSelected = canDelete && selectedJobIds.includes(job.id);
              return (
              <div
                key={job.id}
                className={`rounded-xl border p-3.5 transition ${
                  isSelected
                    ? "border-rose-300 bg-rose-50/30"
                    : "border-slate-200 bg-white"
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      disabled={!canDelete}
                      checked={isSelected}
                      onChange={() => toggleJobSelect(job.id)}
                      aria-label={`勾选导入记录 ${job.filename}`}
                      className="cursor-pointer disabled:cursor-not-allowed disabled:opacity-40"
                    />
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
                    {job.status !== "queued" && job.status !== "running" && (
                      <button
                        type="button"
                        onClick={() => void handleDelete(job)}
                        title="删除导入记录"
                        aria-label="删除导入记录"
                        className="rounded-lg border border-slate-200 p-1.5 text-slate-400 transition hover:border-rose-200 hover:bg-rose-50 hover:text-rose-600"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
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
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
